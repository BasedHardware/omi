import {
  noteTranscriptIDs,
  presentableNoteTitle,
} from '@omi/note-shared/note-sources.mjs';
import { transcriptNotice } from '@/lib/conversationHome';
import type { Conversation } from '@/types/conversation';

/** The server's stand-in title for a recording without a transcript, late or given up. */
const SERVER_NO_TRANSCRIPT_TITLE = "Couldn't transcribe";

interface TitledConversation
  extends Partial<Pick<Conversation, 'status' | 'home_step' | 'transcription_wait'>> {
  structured?: { title?: string | null } | null;
  transcript_segments?: readonly ({ id?: string | null } | null | undefined)[] | null;
}

/**
 * The title as displayed: citation debris (`[s01234]`, `Speaker_00`) repaired against the
 * conversation's transcript. Ordinary bracketed words (`Project [Q3]`) are kept. Display only — edit and save paths keep
 * `structured.title`. Empty when the stored title is empty or only debris. A recording
 * without a transcript says whether it is late or given up, unless someone named it.
 */
export function conversationDisplayTitle(conversation: TitledConversation): string {
  const notice = transcriptNotice(conversation);
  const stored = conversation.structured?.title?.trim();
  if (notice && (!stored || stored === SERVER_NO_TRANSCRIPT_TITLE)) return notice.title;
  return presentableNoteTitle(
    conversation.structured?.title,
    noteTranscriptIDs(conversation.transcript_segments),
  );
}

/** Only a named, visible Omi recording can take a place in the gallery before processing. */
export function isTitledDeviceRecording(row: Conversation): boolean {
  return (
    row.status === 'in_progress' &&
    (row.source == null || row.source === 'omi') &&
    !('deleted' in row && row.deleted) &&
    !row.home_hidden &&
    !row.discarded &&
    !row.is_locked &&
    !row.transcription_wait &&
    row.home_step !== 'failed' &&
    row.home_step !== 'noise' &&
    conversationDisplayTitle(row).trim() !== ''
  );
}
