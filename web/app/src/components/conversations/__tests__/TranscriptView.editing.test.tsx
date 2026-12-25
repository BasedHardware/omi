import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import type { TranscriptSegment } from '@/types/conversation';
import { TranscriptView } from '../TranscriptView';

const segment = (id: string, start: number, speaker_id = 0): TranscriptSegment => ({
  id,
  text: `${id} text`,
  start,
  end: start + 1,
  is_user: false,
  speaker_id,
});

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

it('keeps the block open when moving from one line to the next', async () => {
  const user = userEvent.setup();
  const onSegmentTextChange = vi.fn();
  render(
    <TranscriptView
      segments={[segment('one', 0), segment('two', 1)]}
      conversationId="conversation-1"
      editable
      onSegmentTextChange={onSegmentTextChange}
    />,
  );
  await user.click(screen.getByRole('button', { name: 'Edit transcript text' }));
  await user.type(screen.getByDisplayValue('one text'), '!');
  await user.click(screen.getByDisplayValue('two text'));
  expect(onSegmentTextChange).toHaveBeenCalledWith('one', 'one text!');
  expect(screen.getByDisplayValue('two text')).toHaveFocus();

  await user.type(screen.getByDisplayValue('two text'), '?{Enter}');
  expect(onSegmentTextChange).toHaveBeenLastCalledWith('two', 'two text?');
  expect(screen.queryByRole('textbox')).toBeNull();
});

it('hands over every segment of the clicked block', () => {
  const onSpeakerClick = vi.fn();
  const segments = [segment('one', 0), segment('two', 1), segment('other', 2, 1)];
  render(
    <TranscriptView
      segments={segments}
      conversationId="conversation-1"
      editable
      onSpeakerClick={onSpeakerClick}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Speaker 1' }));
  expect(onSpeakerClick).toHaveBeenCalledWith(segments[0], ['one', 'two']);
});
