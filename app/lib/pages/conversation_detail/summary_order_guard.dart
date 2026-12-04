// Reliability experiment `summary_as_written`: two small rules of the conversation page. Off, both
// answer as the released app behaves (nothing is stale, no stored summary is offered).

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_selection.dart';
import 'package:omi/utils/reliability_experiments.dart';

abstract final class SummaryOrderGuard {
  static const experiment = 'summary_as_written';

  /// Whether the app holds [conversation] with its summary done.
  static bool done(ServerConversation? conversation) => conversation?.v3?.tileState == ConversationTileState.done;

  /// Whether a detail answer must be dropped: the page holds the conversation as done, the answer says
  /// its summary is still to come, and the request was sent before the page saw it done
  /// ([askedWhileDone] false; an answer handed in from a waiting request was asked earlier still, so the
  /// caller passes false for it). Detail reads are ordered only among themselves, while the page shows
  /// the list's row: without this a slow read from before the summary landed overwrites the newer row,
  /// the page goes back to "writing", and the summary section starts its stream and polls again.
  /// The caller reads once more after a drop, so the page ends on a full, current detail row.
  ///
  /// A real rewrite still shows: a request sent after the page saw done is believed. One sent before
  /// it, which the server answered after the rewrite began, is dropped, and the next read shows it.
  static bool stale(ServerConversation? held, ServerConversation? answer, {required bool askedWhileDone}) {
    if (askedWhileDone || held == null || answer == null || held.id != answer.id || !done(held)) return false;
    final state = answer.v3?.tileState;
    if (state != ConversationTileState.writing && state != ConversationTileState.transcribing) return false;
    return ReliabilityExperiments.enabled(experiment);
  }

  /// The summary already stored on a conversation whose summary is being written (a rewrite after late
  /// speech, or text stored before the row reads done): its body, else null. Summary coverage, an owner's edit, or
  /// a section with text distinguishes saved notes from the outline shown before the first summary.
  static String? storedSummary(ServerConversation conversation) {
    if (!ReliabilityExperiments.enabled(experiment)) return null;
    final storedOverview =
        conversation.v3?.summaryCoversThrough != null || (conversation.v3?.userOverview?.trim().isNotEmpty ?? false);
    if (!storedOverview && ConversationSummarySelection.renderSections(conversation.structured.sections).isEmpty) {
      return null;
    }
    final body = ConversationSummarySelection.firstParty(conversation).content.trim();
    return body.isEmpty ? null : body;
  }
}
