import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';

export 'package:omi/utils/analytics/registry/events.g.dart'
    show
        ConversationActionAction,
        ConversationActionSurface,
        ConversationAskOpenedConversationState,
        ConversationDeleteConfirmedSurface;

/// Records one tap on a conversation action (David, 2026-09-24: learn which actions earn their
/// place). Only the action and the surface it came from — never ids, titles or content.
void trackConversationAction(ConversationActionAction action, ConversationActionSurface surface) =>
    const TypedEvents().emit(ConversationAction(action: action, surface: surface));

/// One confirmation per selection, before Undo or any server response.
void trackConversationDeleteConfirmed(ConversationDeleteConfirmedSurface surface, int count) =>
    const TypedEvents().emit(ConversationDeleteConfirmed(surface: surface, count: count));

/// Where a conversation is when Ask is opened on its page: still going, ended but still being
/// transcribed or summarised, or finished. [v3] is the account's v3 answer, which gates every
/// tile-state reader; without it the conversation's own status decides.
ConversationAskOpenedConversationState conversationAskState(ServerConversation conversation, {required bool v3}) {
  final tile = v3 ? conversation.v3?.tileState : null;
  if (tile != null) {
    return switch (tile) {
      ConversationTileState.live => ConversationAskOpenedConversationState.live,
      ConversationTileState.transcribing ||
      ConversationTileState.writing =>
        ConversationAskOpenedConversationState.finishing,
      ConversationTileState.done || ConversationTileState.failed => ConversationAskOpenedConversationState.finished,
    };
  }
  return switch (conversation.status) {
    ConversationStatus.in_progress => ConversationAskOpenedConversationState.live,
    ConversationStatus.processing || ConversationStatus.merging => ConversationAskOpenedConversationState.finishing,
    ConversationStatus.completed || ConversationStatus.failed => ConversationAskOpenedConversationState.finished,
  };
}

/// Records that Ask was opened on a conversation page, with only the state the conversation was in
/// (how often people ask about a conversation that is still going). Sent beside the
/// `Conversation Action` tap, whose released properties cannot change.
void trackConversationAskOpened(ConversationAskOpenedConversationState state) =>
    const TypedEvents().emit(ConversationAskOpened(conversationState: state));
