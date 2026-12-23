// Exercise authenticated playback and cleanup when the selected recording changes.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { OriginalAudio } from '../OriginalAudio';
import { fetchAudioBlob } from '@/lib/api';

vi.mock('@/lib/api', () => ({ fetchAudioBlob: vi.fn() }));
const request = vi.mocked(fetchAudioBlob);
const revoke = vi.fn();

beforeEach(() => {
  request.mockReset();
  revoke.mockReset();
  vi.stubGlobal('URL', { revokeObjectURL: revoke });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('separate phone recording', () => {
  it('shows nothing on previous responses, loads only on demand and releases the blob', async () => {
    const view = render(<OriginalAudio conversationId="one" ids={[]} />);
    expect(view.container.childElementCount).toBe(0);
    view.rerender(<OriginalAudio conversationId="one" ids={['original']} />);
    expect(request).not.toHaveBeenCalled();
    request.mockResolvedValueOnce('blob:one');
    fireEvent.click(screen.getByRole('button'));
    const audio = await screen.findByLabelText('Phone recording');
    expect(audio.getAttribute('src')).toBe('blob:one');
    expect(audio.hasAttribute('autoplay')).toBe(false);
    expect(request).toHaveBeenCalledWith('one', 'original', expect.any(AbortSignal));
    view.unmount();
    expect(revoke).toHaveBeenCalledWith('blob:one');
  });

  it('discards a late response after switching conversations', async () => {
    let resolve!: (url: string) => void;
    request.mockReturnValueOnce(
      new Promise((done) => {
        resolve = done;
      }),
    );
    const view = render(<OriginalAudio conversationId="one" ids={['a']} />);
    fireEvent.click(screen.getByRole('button'));
    view.rerender(<OriginalAudio conversationId="two" ids={['b']} />);
    expect(request.mock.calls[0][2]?.aborted).toBe(true);
    resolve('blob:late');
    await waitFor(() => expect(revoke).toHaveBeenCalledWith('blob:late'));
    expect(view.container.querySelector('audio')).toBeNull();
  });

  it('retries the selected original alone after a refusal', async () => {
    request.mockRejectedValueOnce(new Error('refused')).mockResolvedValueOnce('blob:b');
    const view = render(<OriginalAudio conversationId="one" ids={['a', 'b']} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'b' } });
    fireEvent.click(screen.getByRole('button'));
    fireEvent.click(await screen.findByText(/Try again/));
    await waitFor(() =>
      expect(view.container.querySelector('audio')?.getAttribute('src')).toBe('blob:b'),
    );
    expect(request.mock.calls.map((args) => args[1])).toEqual(['b', 'b']);
  });
});
