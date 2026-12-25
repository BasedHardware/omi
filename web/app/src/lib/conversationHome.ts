/** Conversation processing admission.
 * Only an explicit failed projection overrides status; older servers retain
 * their existing behavior.
 */
import type { Conversation } from '@/types/conversation';

/** Older servers omit home_step and keep the existing status-only behavior. */
export function isConversationProcessing(conversation: Conversation): boolean {
  return conversation.home_step !== 'failed' && conversation.status === 'processing';
}

/** Same words as the phone app shows for this state. */
export const NOT_TRANSCRIBED_TITLE = 'Not transcribed yet';
export const NOT_TRANSCRIBED_BODY =
  'The summary will appear once the transcript is ready.';

/**
 * The audio has no transcript yet, so there is nothing to reprocess: the server refuses
 * the request. Show a status in place of the retry.
 */
export function isNotTranscribed(conversation: Conversation): boolean {
  return (
    conversation.transcription_wait === 'overdue' ||
    conversation.transcription_wait === 'failed'
  );
}

/** Failed rows belong only to Activity when placement is explicitly confirmed. */
export function isFailedConversation(conversation: Conversation): boolean {
  return conversation.home_step === 'failed' || conversation.status === 'failed';
}

export function conversationsForSurface(
  conversations: Conversation[],
  activity: boolean,
  confirmed: boolean,
): Conversation[] {
  if (!confirmed) return activity ? [] : conversations;
  return conversations.filter(
    (conversation) =>
      isFailedConversation(conversation) === activity &&
      (activity || conversation.home_step !== 'noise'),
  );
}
