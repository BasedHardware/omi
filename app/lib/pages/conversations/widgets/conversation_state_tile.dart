import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/pages/conversations/home/home_model.dart' show homeTileState;
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/pages/conversations/widgets/live_conversation_pause_button.dart';
import 'package:omi/pages/conversations/widgets/quiet_status_marks.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/ambient_motion.dart';
import 'package:omi/utils/conversations/early_title.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// A Home row's tile. For an account on v3 it shows where the conversation is in the pipeline:
/// today's breathing dot while it is going, a spinner while its transcript arrives, a pen while its
/// summary is written, and the subject's emoji when done. Otherwise (and for every conversation without
/// v3 fields, or after a rollback leaves them on old documents) it shows the emoji, as before.
///
/// The tile changes in place: live → transcribing → writing → done cross-fade at
/// `OmiMotion.standard`, never a pop, and a screen reader hears when the summary is ready.
class ConversationStateTile extends StatefulWidget {
  const ConversationStateTile({super.key, required this.conversation, this.paused = false});

  final bool paused;

  final ServerConversation conversation;

  static const double extent = 36;

  static double extentOf(BuildContext context) => ExperimentalDesign.of(context) ? 44 : extent;

  static BoxDecoration decorationOf(BuildContext context) => BoxDecoration(
        color: OmiColors.surface2,
        borderRadius: OmiRadius.mdAll,
        border: ExperimentalDesign.of(context) ? Border.all(color: OmiColors.border, width: 0.5) : null,
      );

  /// Reliability experiment `early_title_icon`: whether a row still in the pipeline already shows its
  /// emoji, because the server has fixed its title and emoji ([titledBeforeSummary]); the row's status
  /// line goes on saying what is still being done. Off, always false.
  static bool showsEmojiEarly(ServerConversation conversation, ConversationTileState? state) =>
      state != null && titledBeforeSummary(conversation);

  @override
  State<ConversationStateTile> createState() => _ConversationStateTileState();
}

class _ConversationStateTileState extends State<ConversationStateTile> {
  ConversationTileState? _shown;

  @override
  Widget build(BuildContext context) {
    final conversation = widget.conversation;
    final l10n = context.l10n;
    final state = homeTileState(conversation);
    final previous = _shown;
    _shown = state;
    if (state == ConversationTileState.done &&
        (previous == ConversationTileState.transcribing || previous == ConversationTileState.writing)) {
      final view = View.of(context);
      final direction = Directionality.of(context);
      final message = l10n.finishedSummaryReady;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        SemanticsService.sendAnnouncement(view, message, direction);
      });
    }
    // The emoji of a row whose title and emoji are already fixed; [_shown] still follows the real state.
    final tileState = ConversationStateTile.showsEmojiEarly(conversation, state) ? ConversationTileState.done : state;
    final (Widget child, String? label) = switch (tileState) {
      ConversationTileState.live when widget.paused && LiveConversationPauseButton.pendingIn(context) => (
          const QuietSpinner(size: OmiSpinnerSize.small),
          l10n.waitingForDevice
        ),
      ConversationTileState.live when widget.paused => (
          Icon(Icons.pause_rounded, size: 20, color: OmiColors.textSecondary),
          l10n.paused
        ),
      ConversationTileState.live => (const QuietLiveMark(key: Key('conversation_tile_live')), l10n.live),
      ConversationTileState.transcribing => (
          const QuietSpinner(key: Key('conversation_tile_transcribing'), size: OmiSpinnerSize.small),
          l10n.homeStepTranscribing,
        ),
      ConversationTileState.writing => (
          const ConversationWritingPen(key: Key('conversation_tile_writing')),
          l10n.conversationWritingSummary
        ),
      ConversationTileState.failed => (
          Icon(Icons.error_outline_rounded,
              key: const Key('conversation_tile_failed'), size: 20, color: OmiColors.danger),
          l10n.conversationSummaryFailed,
        ),
      _ => (
          Text(
            conversation.structured.getEmoji(),
            key: const Key('conversation_tile_emoji'),
            // The tile is a fixed size, and an emoji that grew with the text was cut by its edges.
            textScaler: TextScaler.noScaling,
            style: OmiType.title3.copyWith(
              fontSize: ExperimentalDesign.of(context) ? 24 : null,
              fontWeight: FontWeight.w500,
              height: ExperimentalDesign.of(context) ? 1 : null,
              leadingDistribution: ExperimentalDesign.of(context) ? TextLeadingDistribution.even : null,
            ),
          ),
          null,
        ),
    };
    final tile = Container(
      width: ConversationStateTile.extentOf(context),
      height: ConversationStateTile.extentOf(context),
      decoration: ConversationStateTile.decorationOf(context),
      alignment: Alignment.center,
      child: OmiCrossFade(
        alignment: Alignment.center,
        // Done and no-state both show the emoji: one key, so the emoji never cross-fades with itself.
        child: KeyedSubtree(key: ValueKey('tile_${label == null ? 'emoji' : tileState!.name}'), child: child),
      ),
    );
    return label == null ? tile : Semantics(label: label, child: tile);
  }
}

/// The pen that marks a summary being written, on the Home tile and on the conversation page. It
/// nods gently while it writes; still under Reduce Motion.
class ConversationWritingPen extends StatefulWidget {
  const ConversationWritingPen({super.key, this.size = 18});

  final double size;

  @override
  State<ConversationWritingPen> createState() => _ConversationWritingPenState();
}

class _ConversationWritingPenState extends State<ConversationWritingPen> {
  @override
  Widget build(BuildContext context) {
    final pen = Icon(Icons.edit_rounded, size: widget.size, color: OmiColors.textSecondary);
    // A vsync nod repaints for the whole time a summary is writing. Two poses
    // a second apart still read as a pen at work.
    return AmbientMotion(
      builder: (context, active, phase) {
        if (!active) return pen;
        final t = phase.isOdd ? 1.0 : 0.0;
        return RepaintBoundary(
          child: Transform.rotate(
            angle: (t - 0.5) * 0.25,
            child: Transform.translate(offset: Offset((t - 0.5) * 2, 0), child: pen),
          ),
        );
      },
    );
  }
}
