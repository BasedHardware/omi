import { act, fireEvent, render, screen } from '@testing-library/react';
import { it, expect, vi } from 'vitest';
import { useState } from 'react';
import type { Person } from '@/types/user';
import { formatTimestamp } from '../formatTimestamp';
import { TranscriptView } from '../TranscriptView';
import { NoteSections } from '../NoteSections';

it('opens a cited transcript group, focuses it and clears its temporary highlight', () => {
  vi.useFakeTimers();
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  function Panel() {
    const [request, setRequest] = useState<{ id: string; request: number } | null>(null);
    return request ? (
      <TranscriptView
        sourceRequest={request}
        segments={[
          {
            id: 's1',
            text: 'The decision.',
            start: 0,
            end: 2,
            is_user: false,
            speaker_id: 0,
          },
        ]}
      />
    ) : (
      <NoteSections
        sections={[
          { heading: 'Decision', body_markdown: 'Agreed.', source_segment_ids: ['s1'] },
        ]}
        transcriptSegments={[{ id: 's1', start: 0 }]}
        onOpenSource={(id) => setRequest({ id, request: 1 })}
      />
    );
  }
  render(<Panel />);
  fireEvent.click(screen.getByRole('button', { name: 'Show Decision in transcript' }));
  const row = screen.getByText('The decision.').closest('[tabindex]')!;
  expect(scroll).toHaveBeenCalledWith({ behavior: 'smooth', block: 'center' });
  expect(row).toHaveFocus();
  expect(row.className).toContain('ring-2');
  act(() => {
    vi.advanceTimersByTime(2500);
  });
  expect(row.className).not.toContain('ring-2');
  vi.useRealTimers();
});

it('keeps a paused source in view after highlighting and resumes follow on playback changes', () => {
  vi.useFakeTimers();
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  const request = { id: 'cited', request: 1 };
  const segments = [
    {
      id: 'playing',
      text: 'Playing row',
      start: 0,
      end: 2,
      is_user: false,
      speaker_id: 0,
    },
    { id: 'cited', text: 'Cited row', start: 3, end: 4, is_user: false, speaker_id: 1 },
  ];
  const { rerender } = render(
    <TranscriptView currentTime={0} sourceRequest={request} segments={segments} />,
  );
  expect(scroll).toHaveBeenCalledTimes(1);
  expect((scroll.mock.contexts[0] as HTMLElement).textContent).toContain('Cited row');
  const row = screen.getByText('Cited row').closest('[tabindex]')!;
  expect(row).toHaveFocus();
  act(() => {
    vi.advanceTimersByTime(2500);
  });
  expect(row.className).not.toContain('ring-2');
  expect(scroll).toHaveBeenCalledTimes(1);
  rerender(
    <TranscriptView currentTime={1} sourceRequest={request} segments={segments} />,
  );
  expect(scroll).toHaveBeenCalledTimes(2);
  expect((scroll.mock.contexts[1] as HTMLElement).textContent).toContain('Playing row');
  vi.useRealTimers();
});

it('names speech placed with no voice as the phone does, without a number', () => {
  const segment = (
    id: string,
    speaker: string,
    speaker_id: number,
    person_id?: string,
  ) => ({
    id,
    text: id,
    speaker,
    speaker_id,
    person_id,
    start: speaker_id,
    end: speaker_id + 1,
    is_user: false,
  });
  render(
    <TranscriptView
      people={[{ id: 'p-1', name: 'Priya Example' } as Person]}
      segments={[
        segment('one', 'BATCH_UNASSIGNED_a', 2),
        segment('two', 'BATCH_UNASSIGNED_b', 4),
        segment('three', 'BATCH_UNASSIGNED_c', 6, 'p-1'),
        segment('four', 'SPEAKER_01', 1),
      ]}
    />,
  );
  expect(screen.getAllByText('Speaker')).toHaveLength(2);
  expect(screen.getByText('Priya Example')).toBeInTheDocument();
  expect(screen.getByText('Speaker 2')).toBeInTheDocument();
  expect(screen.queryByText(/Speaker [357]/)).toBeNull();
});

it('shows pre-recording speech at zero and preserves elapsed minutes', () => {
  render(
    <TranscriptView
      segments={[
        { id: 'early', text: 'Ready?', start: -5, end: 3, is_user: false, speaker_id: 0 },
        {
          id: 'later',
          text: 'Yes.',
          start: 65.9,
          end: 3665,
          is_user: false,
          speaker_id: 1,
        },
      ]}
    />,
  );
  expect(screen.getByText('0:00 - 0:03')).toBeInTheDocument();
  expect(screen.getByText('1:05 - 61:05')).toBeInTheDocument();
});

it('keeps the speaker sheet hour format and clamps either endpoint', () => {
  expect(formatTimestamp(-5, 'hours')).toBe('0:00');
  expect(formatTimestamp(3, 'hours')).toBe('0:03');
  expect(formatTimestamp(3665.9, 'hours')).toBe('1:01:05');
});
