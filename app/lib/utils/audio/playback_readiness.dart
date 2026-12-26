import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

/// Field values for `Conversation Audio Ready`: when the playable audio is ready, where it came
/// from, how long the reader waited, and how old the conversation was. The age decides how long
/// the phone keeps recent audio, so it is measured from when the recording ended.
abstract final class PlaybackReadiness {
  /// Whole hours since the conversation ended (or started, or was created). -1 when the
  /// conversation's clock is in the future: an unset device clock must not read as a fresh play.
  static int conversationAgeHours(ServerConversation conversation, DateTime now) {
    final endedAt = conversation.finishedAt ?? conversation.startedAt ?? conversation.createdAt;
    final age = now.difference(endedAt);
    if (age.isNegative) return -1;
    return age.inHours;
  }

  static ConversationAudioReadySource serverSource({required bool singleArtifact, bool afterLocalFailure = false}) {
    if (afterLocalFailure) return ConversationAudioReadySource.serverAfterLocalFailure;
    return singleArtifact ? ConversationAudioReadySource.serverConversation : ConversationAudioReadySource.serverParts;
  }
}
