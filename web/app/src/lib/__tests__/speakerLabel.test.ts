import { expect, it } from 'vitest';
import { anonymousSpeakerName } from '@/lib/speakerLabel';

it('numbers a voice, and never speech placed with no voice', () => {
  expect(anonymousSpeakerName({ speaker: 'SPEAKER_01', speaker_id: 1 })).toBe(
    'Speaker 2',
  );
  expect(anonymousSpeakerName({ speaker: 'BATCH_UNASSIGNED_a', speaker_id: 2 })).toBe(
    'Speaker',
  );
});
