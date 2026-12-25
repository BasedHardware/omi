import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { InlineVoiceRecorder } from '../VoiceRecorder';

vi.mock('@/lib/api', () => ({ transcribeVoiceMessage: vi.fn() }));

afterEach(() => vi.unstubAllGlobals());

it('releases the microphone when the chat closed before permission was given', async () => {
  let allow!: (stream: unknown) => void;
  const stop = vi.fn();
  const start = vi.fn();
  vi.stubGlobal(
    'MediaRecorder',
    class {
      static isTypeSupported = () => true;
      start = start;
    },
  );
  vi.stubGlobal('navigator', {
    mediaDevices: { getUserMedia: () => new Promise((resolve) => (allow = resolve)) },
  });
  const { unmount } = render(<InlineVoiceRecorder onTranscript={vi.fn()} />);
  fireEvent.click(screen.getByRole('button'));
  unmount();
  await act(async () => allow({ getTracks: () => [{ stop }] }));
  expect(stop).toHaveBeenCalledOnce();
  expect(start).not.toHaveBeenCalled();
});
