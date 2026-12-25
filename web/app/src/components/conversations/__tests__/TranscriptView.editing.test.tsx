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

it('lets the user scroll during playback and follows again later', () => {
  vi.useFakeTimers();
  const segments = [segment('one', 0), segment('two', 1.5, 1), segment('three', 3, 2)];
  const { container, rerender } = render(
    <TranscriptView segments={segments} currentTime={0.1} />,
  );
  const scroll = vi.mocked(Element.prototype.scrollIntoView);
  expect(scroll).toHaveBeenCalledTimes(1);
  // Time updates inside one block do not pull the page back.
  rerender(<TranscriptView segments={segments} currentTime={0.4} />);
  expect(scroll).toHaveBeenCalledTimes(1);

  fireEvent.wheel(container.firstElementChild!);
  rerender(<TranscriptView segments={segments} currentTime={1.6} />);
  expect(scroll).toHaveBeenCalledTimes(1);

  vi.advanceTimersByTime(5000);
  rerender(<TranscriptView segments={segments} currentTime={3.1} />);
  expect(scroll).toHaveBeenCalledTimes(2);
  vi.useRealTimers();
});
