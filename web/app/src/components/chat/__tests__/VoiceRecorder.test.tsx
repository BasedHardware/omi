import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { InlineVoiceRecorder } from '@/components/chat/VoiceRecorder';
import { transcribeVoiceMessage } from '@/lib/api';
import { setCacheOwner } from '@/lib/cache';

vi.mock('@/lib/api', () => ({ transcribeVoiceMessage: vi.fn() }));

class FakeRecorder {
  static isTypeSupported = () => true;
  state = 'inactive';
  mimeType = 'audio/webm';
  ondataavailable = (_event: { data: Blob }) => {};
  onstop = () => {};
  start() {
    this.state = 'recording';
  }
  stop() {
    this.state = 'inactive';
    this.ondataavailable({ data: new Blob(['audio']) });
    this.onstop();
  }
}

const stopTrack = vi.fn();
const getUserMedia = vi.fn();
const onTranscript = vi.fn();
const click = () => act(async () => void fireEvent.click(screen.getByRole('button')));

beforeEach(() => {
  vi.clearAllMocks();
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: stopTrack }] });
  vi.stubGlobal('MediaRecorder', FakeRecorder);
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } });
  setCacheOwner('first');
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('InlineVoiceRecorder', () => {
  it('appends to the draft edited while transcription was pending', async () => {
    let finish = (_text: string) => {};
    vi.mocked(transcribeVoiceMessage).mockReturnValue(
      new Promise((resolve) => (finish = resolve)),
    );
    const composer = (draft: string) => (
      <InlineVoiceRecorder onTranscript={(words) => onTranscript(draft + words)} />
    );
    const { rerender } = render(composer('old '));
    await click();
    await click();
    rerender(composer('edited '));
    await act(async () => finish('words'));
    expect(onTranscript).toHaveBeenCalledWith('edited words');
  });

  it('hands over the transcript', async () => {
    vi.mocked(transcribeVoiceMessage).mockResolvedValue('hello');
    render(<InlineVoiceRecorder onTranscript={onTranscript} />);
    await click();
    await click();
    expect(onTranscript).toHaveBeenCalledWith('hello');
  });

  it('drops a transcript that arrives after its sign-in ended', async () => {
    let answer = (_text: string) => {};
    vi.mocked(transcribeVoiceMessage).mockReturnValue(
      new Promise((done) => (answer = done)),
    );
    render(<InlineVoiceRecorder onTranscript={onTranscript} />);
    await click();
    await click();
    setCacheOwner('second');
    await act(async () => answer('hello'));
    expect(onTranscript).not.toHaveBeenCalled();
  });

  it('sends nothing recorded before the account changed', async () => {
    const { unmount } = render(<InlineVoiceRecorder onTranscript={onTranscript} />);
    await click();
    setCacheOwner('second');
    unmount();
    expect(stopTrack).toHaveBeenCalled();
    expect(transcribeVoiceMessage).not.toHaveBeenCalled();
  });

  it('releases a microphone granted after it has unmounted', async () => {
    let grant = (_stream: unknown) => {};
    getUserMedia.mockReturnValue(new Promise((done) => (grant = done)));
    const { unmount } = render(<InlineVoiceRecorder onTranscript={onTranscript} />);
    await click();
    unmount();
    await act(async () => grant({ getTracks: () => [{ stop: stopTrack }] }));
    expect(stopTrack).toHaveBeenCalled();
  });
});
