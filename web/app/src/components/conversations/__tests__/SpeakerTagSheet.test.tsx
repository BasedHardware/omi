import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { TranscriptSegment } from '@/types/conversation';
import { usePeople } from '@/hooks/usePeople';
import { SpeakerTagSheet } from '../SpeakerTagSheet';

const assign = vi.hoisted(() => vi.fn(async () => undefined));
const people = vi.hoisted(() => [
  { id: 'person-1', name: 'Ada', created_at: '', updated_at: '' },
]);
vi.mock('@/lib/api', () => ({
  assignBulkTranscriptSegments: assign,
  getPeople: async () => [...people],
}));

const segments: TranscriptSegment[] = ['one', 'two', 'later', 'latest'].map(
  (id, start) => ({ id, text: id, start, end: start + 1, is_user: false, speaker_id: 0 }),
);

beforeEach(() => vi.clearAllMocks());

function Sheet() {
  return (
    <SpeakerTagSheet
      isOpen
      peopleState={usePeople()}
      onClose={vi.fn()}
      conversationId="conversation-1"
      segment={segments[0]}
      blockSegmentIds={['one', 'two']}
      allSegments={segments}
    />
  );
}

const open = () => render(<Sheet />);

it('tags the whole clicked block', async () => {
  open();
  fireEvent.click(await screen.findByText('Ada'));
  expect(screen.getByText('2 untagged segments')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(assign).toHaveBeenCalledWith('conversation-1', ['one', 'two'], {
      isUser: false,
      personId: 'person-1',
    }),
  );
});

it('leaves every other segment unticked once the last tick is removed', async () => {
  open();
  fireEvent.click(await screen.findByText('Tag other segments from this speaker'));
  expect(screen.getByText('2/2 selected')).toBeInTheDocument();
  fireEvent.click(screen.getByText('later'));
  fireEvent.click(screen.getByText('latest'));
  expect(screen.getByText('0/2 selected')).toBeInTheDocument();
});
