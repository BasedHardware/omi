import type { TranscriptSegment } from '@/types/conversation';

/**
 * The name of a voice nobody has named. Speech that was placed with no voice gets no
 * number, as in the phone app: a number would present each gap as another person.
 */
export function anonymousSpeakerName(
  segment: Pick<TranscriptSegment, 'speaker' | 'speaker_id'>,
): string {
  if (segment.speaker?.startsWith('BATCH_UNASSIGNED_')) return 'Speaker';
  return `Speaker ${(segment.speaker_id ?? 0) + 1}`;
}
