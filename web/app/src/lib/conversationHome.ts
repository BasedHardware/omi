/** Conversation processing admission.
 * Only an explicit failed projection overrides status; older servers retain
 * their existing behavior.
 */
import type { Conversation } from '@/types/conversation';

type RecordingState = Partial<
  Pick<Conversation, 'status' | 'home_step' | 'transcription_wait'>
>;

/** Older servers omit home_step and keep the existing status-only behavior. */
export function isConversationProcessing(conversation: RecordingState): boolean {
  return conversation.home_step !== 'failed' && conversation.status === 'processing';
}

/** Same words as the phone app shows for these two states. */
const TRANSCRIPT_LATE = {
  title: 'Not transcribed yet',
  body: 'The summary will appear once the transcript is ready.',
  gaveUp: false,
};
const TRANSCRIPT_FAILED = {
  title: "Couldn't transcribe",
  body: "This recording couldn't be transcribed.",
  gaveUp: true,
};

/**
 * What to say about a recording without a transcript: it is only late, or the server gave
 * up on it. Null for any other conversation. The server refuses to reprocess both kinds.
 */
export function transcriptNotice(
  conversation: RecordingState,
): typeof TRANSCRIPT_LATE | null {
  if (!conversation.transcription_wait) return null;
  // A recording that is being transcribed again keeps its old failure receipt.
  return conversation.transcription_wait === 'failed' &&
    !isConversationProcessing(conversation)
    ? TRANSCRIPT_FAILED
    : TRANSCRIPT_LATE;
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
