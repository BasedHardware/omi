import { createRef } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { AudioPlayer, type AudioPlayerRef } from '../AudioPlayer';
import { getConversationAudioUrlsWithPoll } from '@/lib/api';

vi.mock('@/lib/api', () => ({ getConversationAudioUrlsWithPoll: vi.fn() }));

const combined = {
  id: 'conversation',
  status: 'cached',
  signed_url: 'https://example.test/complete',
  spans: [
    { file_id: 'one', wall_offset: 4, artifact_offset: 0, len: 5 },
    { file_id: 'two', wall_offset: 21, artifact_offset: 5, len: 6 },
  ],
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

it('polls a pending part and maps the combined MP3 in both directions', async () => {
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  vi.mocked(getConversationAudioUrlsWithPoll).mockResolvedValueOnce({
    files: [combined],
    pollAfterMs: null,
  });
  const time = vi.fn();
  const ref = createRef<AudioPlayerRef>();
  const { container } = render(
    <AudioPlayer
      ref={ref}
      conversationId="test"
      audioFiles={[{ id: 'one', status: 'pending' }]}
      onTimeUpdate={time}
    />,
  );
  await waitFor(() =>
    expect(container.querySelector('audio')?.src).toBe(combined.signed_url),
  );
  const audio = container.querySelector('audio')!;
  for (const t of [0, 9, 14, 27]) act(() => ref.current!.playFromTranscript(t));
  expect(play).not.toHaveBeenCalled();
  act(() => ref.current!.playFromTranscript(23));
  expect(play).toHaveBeenCalledTimes(1);
  expect(audio.currentTime).toBe(7);
  audio.currentTime = 5;
  fireEvent.timeUpdate(audio);
  expect(time).toHaveBeenLastCalledWith(21);
  audio.currentTime = 11;
  fireEvent.timeUpdate(audio);
  expect(time).toHaveBeenLastCalledWith(27);
});

it('keeps the original clock for a ready individual file without polling', () => {
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  const ref = createRef<AudioPlayerRef>();
  const { container } = render(
    <AudioPlayer
      ref={ref}
      conversationId="first"
      audioFiles={[
        { id: 'part', status: 'cached', signed_url: 'https://example.test/part' },
      ]}
    />,
  );
  act(() => ref.current!.playFromTranscript(9));
  expect(container.querySelector('audio')?.currentTime).toBe(9);
  expect(getConversationAudioUrlsWithPoll).not.toHaveBeenCalled();
});

it('cancels the previous poll and ignores late URLs when leaving the conversation', async () => {
  let finish!: () => void;
  vi.mocked(getConversationAudioUrlsWithPoll).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = () => resolve({ files: [combined], pollAfterMs: null });
      }),
  );
  const { rerender, container } = render(
    <AudioPlayer
      conversationId="first"
      audioFiles={[{ id: 'part', status: 'pending' }]}
    />,
  );
  const signal = vi.mocked(getConversationAudioUrlsWithPoll).mock.calls[0][1];
  rerender(
    <AudioPlayer
      conversationId="next"
      audioFiles={[{ id: 'next', status: 'unavailable' }]}
    />,
  );
  await act(async () => finish());
  expect(signal?.aborted).toBe(true);
  expect(container.querySelector('audio')).toBeNull();
  expect(container.textContent).toContain('no longer available');
});
