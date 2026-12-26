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
  vi.useRealTimers();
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

it('refreshes an expired URL on request and uses the new transcript spans without autoplay', async () => {
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  const ref = createRef<AudioPlayerRef>();
  const { container, getByRole } = render(
    <AudioPlayer
      ref={ref}
      conversationId="first"
      audioFiles={[
        { id: 'part', status: 'cached', signed_url: 'https://example.test/expired' },
      ]}
    />,
  );
  fireEvent.error(container.querySelector('audio')!);
  expect(getConversationAudioUrlsWithPoll).not.toHaveBeenCalled();
  vi.mocked(getConversationAudioUrlsWithPoll).mockResolvedValueOnce({
    files: [combined],
    pollAfterMs: null,
  });
  fireEvent.click(getByRole('button', { name: 'Retry' }));
  expect(container.querySelector('audio')).toBeNull();
  await waitFor(() =>
    expect(container.querySelector('audio')?.src).toBe(combined.signed_url),
  );
  expect(getConversationAudioUrlsWithPoll).toHaveBeenCalledExactlyOnceWith(
    'first',
    expect.any(AbortSignal),
  );
  act(() => ref.current!.playFromTranscript(12));
  expect(play).not.toHaveBeenCalled();
  act(() => ref.current!.playFromTranscript(23));
  expect(container.querySelector('audio')?.currentTime).toBe(7);
});

it('allows a second manual retry after a failed refresh and respects permanent unavailability', async () => {
  const { container, getByRole, findByText, queryByRole } = render(
    <AudioPlayer conversationId="first" audioFiles={[combined]} />,
  );
  fireEvent.error(container.querySelector('audio')!);
  vi.mocked(getConversationAudioUrlsWithPoll)
    .mockResolvedValueOnce({ files: [], pollAfterMs: null, failed: true })
    .mockResolvedValueOnce({
      files: [{ id: 'conversation', status: 'unavailable' }],
      pollAfterMs: null,
    });
  fireEvent.click(getByRole('button', { name: 'Retry' }));
  await findByText('Failed to load audio');
  fireEvent.click(getByRole('button', { name: 'Retry' }));
  await findByText('Audio is no longer available for this conversation');
  expect(queryByRole('button', { name: 'Retry' })).toBeNull();
  expect(container.querySelector('audio')).toBeNull();
  expect(getConversationAudioUrlsWithPoll).toHaveBeenCalledTimes(2);
});

it('ignores a late manual retry when switching to another playable conversation', async () => {
  let finish!: () => void;
  vi.mocked(getConversationAudioUrlsWithPoll).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = () => resolve({ files: [combined], pollAfterMs: null });
      }),
  );
  const { container, rerender, getByRole } = render(
    <AudioPlayer conversationId="old" audioFiles={[combined]} />,
  );
  fireEvent.error(container.querySelector('audio')!);
  fireEvent.click(getByRole('button', { name: 'Retry' }));
  const signal = vi.mocked(getConversationAudioUrlsWithPoll).mock.calls[0][1];
  const next = { ...combined, signed_url: 'https://example.test/next' };
  rerender(<AudioPlayer conversationId="next" audioFiles={[next]} />);
  await act(async () => finish());
  expect(signal?.aborted).toBe(true);
  expect(getConversationAudioUrlsWithPoll).toHaveBeenCalledTimes(1);
  expect(container.querySelector('audio')?.src).toBe(next.signed_url);
});

it('does not replace an expired part with a different part', async () => {
  const { container, getByRole, findByText } = render(
    <AudioPlayer conversationId="first" audioFiles={[{ ...combined, id: 'one' }]} />,
  );
  fireEvent.error(container.querySelector('audio')!);
  vi.mocked(getConversationAudioUrlsWithPoll).mockResolvedValueOnce({
    files: [{ ...combined, id: 'two' }],
    pollAfterMs: null,
  });
  fireEvent.click(getByRole('button', { name: 'Retry' }));
  await findByText('Failed to load audio');
  expect(container.querySelector('audio')).toBeNull();
});

it('follows a pending retry to a new file and preserves the selected speed', async () => {
  const { container, getByRole } = render(
    <AudioPlayer conversationId="first" audioFiles={[combined]} />,
  );
  fireEvent.click(getByRole('button', { name: '1x' }));
  fireEvent.click(getByRole('button', { name: '1.5x' }));
  fireEvent.error(container.querySelector('audio')!);
  vi.mocked(getConversationAudioUrlsWithPoll)
    .mockResolvedValueOnce({
      files: [{ id: 'conversation', status: 'pending' }],
      pollAfterMs: 1,
    })
    .mockResolvedValueOnce({
      files: [{ ...combined, signed_url: 'https://example.test/new' }],
      pollAfterMs: null,
    });
  fireEvent.click(getByRole('button', { name: 'Retry' }));
  await waitFor(() =>
    expect(container.querySelector('audio')?.src).toBe('https://example.test/new'),
  );
  const audio = container.querySelector('audio')!;
  fireEvent.loadedMetadata(audio);
  expect(audio.playbackRate).toBe(1.5);
  expect(getConversationAudioUrlsWithPoll).toHaveBeenCalledTimes(2);
});

const PROCESSING = 'Audio is still processing — try again shortly';
const part = { id: 'part', status: 'pending' };

async function loadFor(
  ms: number,
  ...answers: Awaited<ReturnType<typeof getConversationAudioUrlsWithPoll>>[]
) {
  vi.useFakeTimers();
  const poll = vi.mocked(getConversationAudioUrlsWithPoll);
  answers.slice(0, -1).forEach((answer) => poll.mockResolvedValueOnce(answer));
  poll.mockResolvedValue(answers.at(-1)!);
  const audioFiles = [part];
  const view = render(<AudioPlayer conversationId="first" audioFiles={audioFiles} />);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
  return view;
}

it.each([
  ['a pending file', { files: [part], pollAfterMs: 3000 }],
  ['an empty list with a poll hint', { files: [], pollAfterMs: 5000 }],
])('says still processing only after the deadline for %s', async (_, answer) => {
  const { container, getByRole } = await loadFor(80_000, answer);
  expect(container.textContent).not.toContain(PROCESSING);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(15_000);
  });
  expect(container.textContent).toContain(PROCESSING);
  getByRole('button', { name: 'Retry' });
});

it('stops at once and says the audio is unavailable when the server has none', async () => {
  const { container, queryByRole } = await loadFor(0, { files: [], pollAfterMs: null });
  expect(container.textContent).toBe(
    'Audio is no longer available for this conversation',
  );
  expect(queryByRole('button', { name: 'Retry' })).toBeNull();
  expect(getConversationAudioUrlsWithPoll).toHaveBeenCalledTimes(1);
});

it('stops at once with Retry for a file with no link that is not pending', async () => {
  const { container } = await loadFor(0, {
    files: [{ id: 'part', status: 'cached' }],
    pollAfterMs: null,
  });
  expect(container.textContent).toBe('Failed to load audioRetry');
  expect(getConversationAudioUrlsWithPoll).toHaveBeenCalledTimes(1);
});

it('says failed to load, with Retry, when no answer could be read', async () => {
  const { container } = await loadFor(95_000, {
    files: [],
    pollAfterMs: null,
    failed: true,
  });
  expect(container.textContent).toBe('Failed to load audioRetry');
});

it('plays once pending audio gets a link, also after a failed request', async () => {
  const { container } = await loadFor(
    7000,
    { files: [part], pollAfterMs: 3000 },
    { files: [], pollAfterMs: null, failed: true },
    { files: [combined], pollAfterMs: null },
  );
  expect(container.querySelector('audio')?.src).toBe(combined.signed_url);
});
