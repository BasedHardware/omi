import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_selection.dart';

/// Experimental design: whether the conversation page offers its Summary tab.
///
/// The app decides from what the server sent, with no thresholds of its own: a conversation the
/// server still reports as going or being written has a Summary tab only once a read of it carried
/// summary text. Any other conversation keeps the tab, which is where a missing summary is
/// generated or retried.
abstract final class SummaryTabPresence {
  /// The fetched conversation carries summary text: Omi's own, an app's, or a stored live recap.
  static bool fetched(ServerConversation conversation) {
    if (ConversationSummarySelection.select(conversation).kind != ConversationSummaryKind.empty) return true;
    final recap = conversation.v3?.liveSummary?.structured;
    if (recap == null) return false;
    return recap.overview.trim().isNotEmpty || ConversationSummarySelection.renderSections(recap.sections).isNotEmpty;
  }

  static bool hidden(ServerConversation conversation) =>
      (conversation.status == ConversationStatus.in_progress || conversation.status == ConversationStatus.processing) &&
      !fetched(conversation);
}
